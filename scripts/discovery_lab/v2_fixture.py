"""The offline world of a dry run of v2: the outside a run of `app/discovery/*` asks, made up.

`record-v2 --dry-run` records a case of the fixture topics through the same
recording transports a live case uses (`exchanges.py`), with this world in
place of the outside, so the whole loop -- record, replay, metrics -- runs on
any machine without a key or a socket. Everything here is synthetic: the
articles of `fixtures/fixture_channel.json` on `.example` hosts, their pages
and a feed made of them, a search that finds them, vectors of their words,
and a model that plans by the brief, grades by the fixture's selections and
joins no pair. None of it says anything of the quality of a search.

- **The plan** (`query_plan.v1`): the brief's label, its aspects, its keywords
  and entities, in the languages of the brief -- what a model would propose,
  in words the code's checks accept.
- **The search**: every query finds the topic's articles; a `site:` query those
  of its site. A deferred operation is done at its first poll.
- **The pages**: an article with its date in JSON-LD and a body of
  `text_chars` characters; one with no `text_chars` has no text.
- **The feeds**: the catalogue's feed of a site lists that site's articles.
- **The vectors**: the words of a text, hashed by their first five letters into
  256 places -- texts in the same words are close.
- **The grades**: 2 for a card the fixture's `model_selects` names, 1 for one
  with a word of the topic's v1 rubric, 0 otherwise; the pairs -- never one event.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from email.utils import format_datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from xml.sax.saxutils import escape as xml_escape

from scripts.discovery_lab import ensure_repo_app
from scripts.discovery_lab.contract import Topic, issue_moment, to_utc
from scripts.discovery_lab.exchanges import Outside, chat_task
from scripts.discovery_lab.retrieval.fixture import FIXTURE_CHANNEL_FILE, load_fixture

DIMS = 256
MODEL_VERSION = "fixture-2026-10"
_WORD = re.compile(r"\w+")
_CARD = re.compile(r"<<<КАРТОЧКА (\S+) (\S+)>>>\n(.*?)\n<<<КОНЕЦ \2>>>", re.DOTALL)
_PAIR = re.compile(r"<<<ПАРА (\S+) (\S+)>>>\n(.*?)\n<<<КОНЕЦ \2>>>", re.DOTALL)
_BRIEF = re.compile(r"<<<БРИФ (\S+)>>>\n(.*?)\n<<<КОНЕЦ \1>>>", re.DOTALL)
_SIZE = re.compile(r"Нужно запросов: (\d+)\.")
_SITE = re.compile(r"(?:^|\s)site:(\S+)")
_WINDOWS = {"PERIOD_DAY": timedelta(hours=24), "PERIOD_2_WEEKS": timedelta(days=14), "PERIOD_MONTH": timedelta(days=31)}


def bag_of_words(text: str, dims: int = DIMS) -> list[float]:
    """An invented vector of a text: each word's first five letters hashed to a place with a sign."""

    values = [0.0] * dims
    values[0] = 0.01
    for word in _WORD.findall((text or "").casefold().replace("ё", "е")):
        if len(word) < 3 and not word.isdigit():
            continue
        digest = hashlib.sha256(word[:5].encode("utf-8")).digest()
        place = 1 + int.from_bytes(digest[:4], "big") % (dims - 1)
        values[place] += 1.0 if digest[4] & 1 else -1.0
    return values


def _completion(content: Mapping[str, Any], *, model: str, prompt: str) -> bytes:
    text = json.dumps(content, ensure_ascii=False)
    body = {
        "id": "fixture-completion",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": len(prompt) // 4, "completion_tokens": len(text) // 4, "total_tokens": (len(prompt) + len(text)) // 4},
    }
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


class FixtureWorld:
    """The outside of one topic-day of the dry run: its articles, their pages, a feed, a search, vectors, a model."""

    def __init__(self, topic: Topic, day: str, *, path: Path = FIXTURE_CHANNEL_FILE) -> None:
        fixture = load_fixture(path)
        self.topic = topic
        self.issue = issue_moment(day)
        self.articles = [
            article
            for article in fixture["topics"].get(topic.topic_id, [])
            if str(article.get("url", "")).startswith(("http://", "https://"))
        ]
        self.selects = [fragment.casefold() for fragment in fixture.get("model_selects", {}).get(topic.topic_id, [])]
        self.words = [word.casefold().rstrip("*") for word in topic.v1_keywords if len(word) >= 3]
        self.feeds = {
            str(source["feed_url"]): urlsplit(str(source["url"])).hostname or ""
            for source in topic.v2_catalog
            if source.get("feed_url")
        }
        self._operations: dict[str, str] = {}

    # --- the dates of the articles ------------------------------------------------------------------

    def published(self, article: Mapping[str, Any]) -> datetime | None:
        offset = article.get("published_offset_hours")
        return None if offset is None else to_utc(self.issue + timedelta(hours=float(offset)))

    # --- the model ------------------------------------------------------------------------------

    def chat(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        body = json.loads(data.decode("utf-8"))
        system, user = str(body["messages"][0]["content"]), str(body["messages"][1]["content"])
        task = chat_task(system)
        model = str(body.get("model") or "fixture-model")
        if task == "query_plan":
            return _completion(self._plan(user), model=model, prompt=user)
        if task == "candidate_grades":
            return _completion({"grades": [self._grade(token, text) for token, _mark, text in _CARD.findall(user)]}, model=model, prompt=user)
        if task == "story_pairs":
            return _completion({"pairs": [{"id": token, "same_event": False} for token, _mark, _text in _PAIR.findall(user)]}, model=model, prompt=user)
        raise OSError(f"the fixture model does not answer {task}")

    def _plan(self, user: str) -> dict[str, Any]:
        found = _BRIEF.search(user)
        brief = json.loads(found.group(2)) if found else {}
        size = int(_SIZE.search(user).group(1)) if _SIZE.search(user) else 12
        languages = [language for language in brief.get("languages") or ["ru"] if language in ("ru", "en")] or ["ru"]
        queries: list[dict[str, Any]] = []
        seen: set[str] = set()

        def add(text: str, lang: str, kind: str, covers: Sequence[str] = ()) -> None:
            words = " ".join(str(text or "").split())[:120]
            if words and words.casefold() not in seen and lang in languages and len(queries) < size:
                seen.add(words.casefold())
                queries.append({"text": words, "lang": lang, "kind": kind, "covers": list(covers), "site": None, "region_hint": None})

        add(brief.get("label_ru") or "", "ru", "core")
        add(brief.get("label_en") or "", "en", "core")
        for aspect in brief.get("include") or []:
            add(f"{brief.get('label_ru') or ''} {aspect.get('ru') or ''}", "ru", "aspect", (aspect.get("id"),))
            add(f"{brief.get('label_en') or ''} {aspect.get('en') or ''}", "en", "aspect", (aspect.get("id"),))
        for entity in brief.get("entities") or []:
            add(f"{entity.get('name') or ''} новости", "ru", "entity", (entity.get("id"),) if entity.get("user") else ())
        for word in brief.get("keywords") or []:
            add(f"{word} новости", "ru", "synonym")
        add(f"новости {brief.get('label_ru') or ''} сегодня", "ru", "headline")
        add(f"{brief.get('label_en') or ''} news today", "en", "headline")
        for number, query in enumerate(queries, start=1):
            query["id"] = f"q{number:02d}"
        return {
            "queries": queries,
            "negative_terms": {"ru": ["вакансии", "реклама"], "en": ["jobs"]},
            "hyde_texts": [{"lang": "ru", "text": f"{brief.get('label_ru') or ''}: главное за день"[:300]}],
        }

    def _grade(self, token: str, text: str) -> dict[str, Any]:
        folded = text.casefold()
        title = folded.split("\n", 1)[0]
        if any(fragment in title for fragment in self.selects):
            relevance = 2
        elif any(word in folded for word in self.words):
            relevance = 1
        else:
            relevance = 0
        return {
            "id": token,
            "relevance": relevance,
            "is_news": True,
            "freshness_doubt": False,
            "aspects": [1] if relevance else [],
            "policy_flags": [],
            "injection_suspected": False,
            "why_ru": "фикстура",
        }

    # --- the search -----------------------------------------------------------------------------

    def search_post(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        path = urlsplit(url).path
        body = json.loads(data.decode("utf-8"))
        if path.endswith("/v2/wordstat/topRequests"):
            phrase = str(body.get("phrase") or "")
            results = [{"phrase": f"{phrase} новости", "count": "900"}, {"phrase": f"{phrase} сегодня", "count": "400"}]
            return json.dumps({"totalCount": "1300", "results": results, "associations": []}, ensure_ascii=False).encode("utf-8")
        query = str((body.get("query") or {}).get("queryText") or "")
        period = str(body.get("period") or "")
        if path.endswith("/v2/web/search"):
            return json.dumps({"rawData": base64.b64encode(self.results_xml(query, period)).decode("ascii")}).encode("utf-8")
        operation = "fx" + hashlib.sha256(f"{query}\n{period}".encode()).hexdigest()[:18]
        self._operations[operation] = f"{query}\n{period}"
        return json.dumps({"done": False, "id": operation, "description": "WEB search async"}).encode("utf-8")

    def search_get(self, url: str, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        operation = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
        asked = self._operations.get(operation)
        if asked is None:
            raise OSError("an operation the fixture never started")
        query, _sep, period = asked.partition("\n")
        answer = {
            "id": operation,
            "done": True,
            "description": "WEB search async",
            "response": {
                "@type": "type.googleapis.com/yandex.cloud.searchapi.v2.WebSearchResponse",
                "rawData": base64.b64encode(self.results_xml(query, period)).decode("ascii"),
            },
        }
        return json.dumps(answer).encode("utf-8")

    def results_xml(self, query: str, period: str = "") -> bytes:
        site = _SITE.search(query)
        host = site.group(1).lower() if site else None
        # The search keeps to its window, as `period` asks (`04` §1.1): an older article is found by its feed only.
        window = _WINDOWS.get(period)
        groups = []
        for article in self.articles:
            article_host = (urlsplit(article["url"]).hostname or "").lower()
            if host is not None and article_host != host and not article_host.endswith("." + host):
                continue
            moment = self.published(article)
            if window is not None and moment is not None and moment < self.issue - window:
                continue
            modtime = moment.strftime("%Y%m%dT%H%M%S") if moment is not None else ""
            groups.append(
                f'<group><doccount>1</doccount><doc><url>{xml_escape(article["url"])}</url><domain>{xml_escape(article_host)}</domain>'
                f"<title>{xml_escape(article['title'])}</title><headline>{xml_escape(article.get('summary') or '')}</headline>"
                f"<modtime>{modtime}</modtime><passages><passage>{xml_escape(article.get('summary') or article['title'])}</passage></passages>"
                f"<properties><_PassagesType>0</_PassagesType><lang>{article.get('lang') or 'ru'}</lang></properties>"
                "<mime-type>text/html</mime-type></doc></group>"
            )
        stamp = self.issue.strftime("%Y%m%dT%H%M%S")
        return (
            f'<?xml version="1.0" encoding="utf-8"?><yandexsearch version="1.0"><response date="{stamp}">'
            f'<found priority="all">{len(groups)}</found><results><grouping>{"".join(groups)}</grouping></results>'
            "</response></yandexsearch>"
        ).encode("utf-8")

    # --- the vectors ----------------------------------------------------------------------------

    def vectors(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        body = json.loads(data.decode("utf-8"))
        text = str(body.get("text") or "")
        dims = int(body.get("dim") or DIMS)
        answer = {"embedding": bag_of_words(text, dims), "numTokens": str(len(text.split()) + 2), "modelVersion": MODEL_VERSION}
        return json.dumps(answer).encode("utf-8")

    # --- the web --------------------------------------------------------------------------------

    def page(self, article: Mapping[str, Any]) -> str:
        title = str(article["title"])
        summary = str(article.get("summary") or "")
        moment = self.published(article)
        date = f',"datePublished":"{moment.strftime("%Y-%m-%dT%H:%M:%SZ")}"' if moment is not None else ""
        head = f'<script type="application/ld+json">{{"@type":"NewsArticle","headline":{json.dumps(title, ensure_ascii=False)}{date}}}</script>'
        chars = int(article.get("text_chars") or 0)
        english = article.get("lang") == "en"
        paragraphs = [f"<p>{escape(summary)}</p>"] if summary else []
        written = len(summary)
        number = 0
        while written < chars:
            number += 1
            if english:
                sentence = f"Detail {number} of the story about {title.lower()} as the synthetic page tells it, with nothing true in it."
            else:
                sentence = f"Подробность {number} материала «{title}» на синтетической странице: ничего настоящего в ней нет."
            paragraphs.append(f"<p>{escape(sentence)}</p>")
            written += len(sentence)
        return (
            f"<!DOCTYPE html><html lang='{'en' if english else 'ru'}'><head><meta charset='utf-8'><title>{escape(title)}</title>{head}</head>"
            f"<body><nav>Главная | Новости</nav><article><h1>{escape(title)}</h1>{''.join(paragraphs)}</article>"
            "<footer>© synthetic</footer></body></html>"
        )

    def feed(self, host: str) -> str:
        items = []
        for article in self.articles:
            if (urlsplit(article["url"]).hostname or "").lower() != host:
                continue
            moment = self.published(article)
            date = f"<pubDate>{format_datetime(moment)}</pubDate>" if moment is not None else ""
            items.append(
                f"<item><title>{xml_escape(article['title'])}</title><link>{xml_escape(article['url'])}</link>"
                f"<description>{xml_escape(article.get('summary') or '')}</description>{date}</item>"
            )
        return f'<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel><title>{host}</title>{"".join(items)}</channel></rss>'

    def web(self, service: Any, monotonic: Callable[[], float], now: Callable[[], datetime] | None = None) -> FixtureWeb:
        return FixtureWeb(self, service, monotonic)

    def outside(self) -> Outside:
        """The outside of the dry run, as `exchanges.recording_transports` takes it."""

        return Outside(
            chat=self.chat,
            search_post=self.search_post,
            search_get=self.search_get,
            vectors=self.vectors,
            web=self.web,
            keys=("lab-dry-run", "lab-dry-run", "lab-dry-run"),
        )


class FixtureWeb:
    """A fetcher of the fixture world: the questions of the run first, as the product's fetcher asks them."""

    def __init__(self, world: FixtureWorld, service: Any, monotonic: Callable[[], float]) -> None:
        ensure_repo_app()
        from app.discovery.fetcher import FetchLimits
        from app.discovery.policy.index import load_index

        self.world = world
        self.index = load_index(service.db)
        self.freshness = service.register_freshness
        self.limits = FetchLimits()
        self.clock = monotonic
        self._pages = {article["url"]: article for article in world.articles}

    def fetch(self, url: str, *, kind: str, scope: Any, permit: Callable[[], str | None], validators: Any = None) -> Any:
        from app.discovery.fetcher import GATE_REGISTERS, GATE_TOPIC, REASON_REGISTERS_STALE, REASON_TOPIC, FetchError, FetchResult
        from app.discovery.policy.source_level import S, admit_url

        reason = permit()
        if reason:
            raise FetchError(REASON_TOPIC, gate=GATE_TOPIC, refs=(str(reason),))
        stale = tuple(self.freshness.stale())
        if stale:
            raise FetchError(REASON_REGISTERS_STALE, gate=GATE_REGISTERS, refs=stale)
        decision = admit_url(url, self.index)
        if decision.blocks:
            raise FetchError(decision.reason or "excluded_address", gate=S, refs=decision.refs)
        if url in self.world.feeds:
            body, media = self.world.feed(self.world.feeds[url]).encode("utf-8"), "application/rss+xml"
        elif url in self._pages:
            body, media = self.world.page(self._pages[url]).encode("utf-8"), "text/html"
        else:
            return FetchResult(url=url, final_url=url, status=404, headers={}, body=b"", media_type=None, charset=None, redirects=0, elapsed_ms=0)
        return FetchResult(
            url=url,
            final_url=url,
            status=200,
            headers={"content-type": f"{media}; charset=utf-8"},
            body=body,
            media_type=media,
            charset="utf-8",
            redirects=0,
            elapsed_ms=0,
            robots="allowed",
        )
