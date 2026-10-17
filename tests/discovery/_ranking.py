"""The two models of a run's ranking, from memory: AI Studio's vectors and DeepSeek's grades (step DS-3.3).

No network (`tests/conftest.py`): both are transports handed to the real
clients -- `EmbeddingClient` and `DiscoveryChat` -- so every request still
goes through `require_billing`, the paid context and the ledger.

- `Vectors` answers `textEmbedding` with a vector of the text's words: each
  word's first five letters hashed to one of 256 places, so two texts about
  the same thing in the same words are close and others are not -- invented,
  never a model's.
- `Grader` answers `candidate_grades` and `story_pairs`: it reads the cards
  out of their fences and grades each by `judge(text)`, alone -- a model that
  sees one card at a time -- unless a test gives it another behaviour. Every
  request is recorded with its kind, its cards and the locks held at it.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.db import lock_state
from app.discovery import embeddings as emb
from app.discovery.embeddings import EmbeddingClient
from app.discovery.llm_client import DiscoveryChat
from app.service import AINewsService
from tests._topic_policy import chat_bytes

GRADES_KEY = "test-grades-key-0000"
VERSION = "13.10.2026"
_WORD = re.compile(r"\w+")
_CARD = re.compile(r"<<<КАРТОЧКА (\S+) (\S+)>>>\n(.*?)\n<<<КОНЕЦ \2>>>", re.DOTALL)
_PAIR = re.compile(r"<<<ПАРА (\S+) (\S+)>>>\n(.*?)\n<<<КОНЕЦ \2>>>", re.DOTALL)
_MARK = re.compile(r"<<<БРИФ (\S+)>>>")


# The words of the topic of the tests' brief (housing in Kazan), each a place of
# its own: what a model's vector would make close, the rest is hashed apart.
TOPIC_STEMS = ("жиль", "жиле", "ипоте", "застр", "новос", "кварт", "казан", "недви", "дом", "домов", "домах", "жило")


def bag_of_words(text: str, dims: int = emb.DIMS) -> list[float]:
    """A vector of a text's words: invented, the same every time, close for texts on the same topic.

    The stems of the topic weigh three and have places of their own; every
    other word goes to one of the remaining places with a sign, so a chance
    collision of two words is as likely to push apart as together.
    """

    values = [0.0] * dims
    values[0] = 0.01
    reserved = len(TOPIC_STEMS) + 1
    for word in _WORD.findall(text.casefold().replace("ё", "е")):
        if len(word) < 3 and not word.isdigit():
            continue
        stem = next((index for index, prefix in enumerate(TOPIC_STEMS, start=1) if word.startswith(prefix)), None)
        if stem is not None:
            values[stem] += 3.0
            continue
        digest = hashlib.sha256(word[:5].encode("utf-8")).digest()
        place = reserved + int.from_bytes(digest[:4], "big") % (dims - reserved)
        values[place] += 1.0 if digest[4] & 1 else -1.0
    return values


class Vectors:
    """AI Studio's `textEmbedding` from memory: every request recorded, its thread and the locks it was sent under."""

    def __init__(self, service: AINewsService) -> None:
        self.service = service
        self.texts: list[str] = []
        self.locks: list[tuple[bool, bool, bool]] = []
        self.fail: BaseException | None = None
        self._lock = threading.Lock()

    def post(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        body = json.loads(data.decode("utf-8"))
        with self._lock:
            self.texts.append(body["text"])
            self.locks.append(
                (
                    self.service.db.lock._is_owned(),
                    self.service.generation_lock._is_owned(),
                    getattr(lock_state, "store_holds", 0) > 0,
                )
            )
        if self.fail is not None:
            raise self.fail
        answer = {"embedding": bag_of_words(body["text"]), "numTokens": str(len(body["text"].split()) + 3), "modelVersion": VERSION}
        return json.dumps(answer).encode("utf-8")

    def client(self, clock: Any, *, sleep: Callable[[float], None] | None = None) -> EmbeddingClient:
        """The service's client of the vectors over this transport, on the test's clocks, one request at a time.

        Its limiter's waits do not move the test's clock unless `sleep` says
        so: eight requests a second would otherwise shift every moment a test
        of the run's day pins.
        """

        return EmbeddingClient(
            self.service,
            post_bytes=self.post,
            clock=clock,
            monotonic=clock.monotonic,
            sleep=sleep or (lambda _seconds: None),
            workers=1,
        )


@dataclass(frozen=True)
class Asked:
    """One request of the grader: the kind, the cards (or pairs) by id with their text, the mark, the locks."""

    kind: str
    ids: tuple[str, ...]
    texts: dict[str, str]
    mark: str
    user: str
    locks: tuple[bool, bool, bool]


def grade_row(token: str, relevance: int, **changes: Any) -> dict[str, Any]:
    row = {
        "id": token,
        "relevance": relevance,
        "is_news": True,
        "freshness_doubt": False,
        "aspects": [1],
        "policy_flags": [],
        "injection_suspected": False,
        "why_ru": "по теме канала",
    }
    row.update(changes)
    return row


def on_topic(text: str) -> dict[str, Any]:
    """The default judge: 2 for a card about housing or mortgages in Kazan, 1 for one about housing, else 0."""

    folded = text.casefold()
    housing = any(word in folded for word in ("ипотек", "застрой", "новострой", "жиль", "квартир", "дом"))
    kazan = "казан" in folded
    return {"relevance": 2 if housing and kazan else 1 if housing else 0}


@dataclass
class Grader:
    """DeepSeek from memory for the grades and the pairs. `judge(text) -> fields of a grade` decides a card alone.

    `answer(asked) -> body` replaces the whole answer when a test needs a
    model that misbehaves; `same_event(a, b)` decides a pair; `before(asked)`
    runs before the answer -- a slow model moves the clock there, a process
    that dies raises there.
    """

    service: AINewsService
    judge: Callable[[str], dict[str, Any]] = on_topic
    answer: Callable[[Asked], Any] | None = None
    same_event: Callable[[str, str], bool] = lambda _a, _b: False
    before: Callable[[Asked], None] | None = None
    prompt_tokens: int = 4700
    completion_tokens: int = 500
    asked: list[Asked] = field(default_factory=list)

    def __call__(self, url: str, data: bytes, *, headers: dict[str, str], timeout: float, max_bytes: int) -> bytes:
        body = json.loads(data.decode("utf-8"))
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        pairs = "ПАРА" in user and "сообщают ли они об одном" in system
        found = _PAIR.findall(user) if pairs else _CARD.findall(user)
        mark = found[0][1] if found else (_MARK.search(user).group(1) if _MARK.search(user) else "")
        asked = Asked(
            kind="story_pairs" if pairs else "candidate_grades",
            ids=tuple(token for token, _mark, _text in found),
            texts={token: text for token, _mark, text in found},
            mark=mark,
            user=user,
            locks=(
                self.service.db.lock._is_owned(),
                self.service.generation_lock._is_owned(),
                getattr(lock_state, "store_holds", 0) > 0,
            ),
        )
        self.asked.append(asked)
        if self.before is not None:
            self.before(asked)
        if self.answer is not None:
            content = self.answer(asked)
        elif pairs:
            content = {"pairs": [{"id": token, "same_event": self._pair(text)} for token, text in asked.texts.items()]}
        else:
            content = {"grades": [grade_row(token, **self.judge(text)) for token, text in asked.texts.items()]}
        if isinstance(content, (bytes, BaseException)):
            if isinstance(content, BaseException):
                raise content
            return content
        return chat_bytes(content, prompt_tokens=self.prompt_tokens, completion_tokens=self.completion_tokens)

    def _pair(self, text: str) -> bool:
        first, _sep, second = text.partition("\nБ.\n")
        return self.same_event(first, second)

    def grades(self) -> list[Asked]:
        return [asked for asked in self.asked if asked.kind == "candidate_grades"]

    def chat(self) -> Callable[[], DiscoveryChat]:
        """The factory of the run's client of DeepSeek: a key of its own, so the plan's client keeps the service's."""

        settings = self.service.settings.model_copy(update={"deepseek_api_key": GRADES_KEY})
        return lambda: DiscoveryChat(settings, post_bytes=self, record_usage=self.service._store_usage)

