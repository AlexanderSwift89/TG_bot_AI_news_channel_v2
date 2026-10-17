"""The transports of the v2 adapter: what `app/discovery/*` asks of the outside, kept by the hash of the request.

Step DS-3.10 of `docs/discovery/stage2/plan.md`: the lab runs a case through
the product's own code (`pipelines/v2.py`), and only the transports are the
lab's. Each one stands in a seam the product already has -- `post_bytes` and
`get_bytes` of `DiscoveryChat`, `SearchClient` and `EmbeddingClient`, the
fetcher a run makes for each pass of its fetches -- so nothing of
`app/discovery/*` is rewritten here; what the product sends and reads is its
own, and so is everything it decides in between.

**A key a request.** A request is kept under the sha256 of what it asks:
- a chat completion -- under `model/`, as stage 1 keeps a model's answer: the
  task, the provider and `prompt_sha256(system, user)` (`model_answers.py`);
  `RecordedModelAnswers` finds it again. The task is told by the system part,
  a prompt of the catalogue (`app/prompts/`): `query_plan`, `candidate_grades`,
  `story_pairs`. The provider's answer is kept whole (`response.raw`), so the
  product reads the same completion -- its text, its finish reason and the
  usage the ledger prices -- on every replay;
- a request of the Search API -- its path and its JSON without `folderId`: the
  lab's folder is no part of the question;
- a poll of a deferred operation -- the key of its submission, its occurrence,
  and the poll's number;
- a vector -- the model, the dimension and the text, without the folder of
  `modelUri`;
- a fetch -- its kind and its address. The live fetcher's answer is kept as
  it reached the run (`FetchResult`): the gates, `robots.txt`, the redirects
  and the limits ran when it was recorded; the extraction, the feeds' reading
  and everything after run again on every replay.

**In order.** The same key asked again is its next recording: the second
poll of a feed, the third poll of an operation. The run of a case is a
function of the answers (the lab's clock is simulated, `pipelines/v2.py`), so
a replay asks in the order the recording did. A key not recorded, or asked
more often than it was, is a miss: the transport refuses it -- the product
takes that for a failure of the network and goes its own way -- and the case
is failed afterwards when the replay is strict, as a v1 replay is
(`errors.ReplayMiss`). A recording keeps every session it was made in; a
replay reads the latest.

What is written: no header -- the keys travel there -- and no folder; a
record that still holds the value of a lab secret is refused by the store
(`storage.py`). Answers of the open web go to `data/`, never to git.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import Message
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit

from scripts.discovery_lab import ensure_repo_app
from scripts.discovery_lab.contract import EXCHANGE_DIR, MODEL_DIR, iso_utc, recording_moment
from scripts.discovery_lab.errors import LabError, ReplayMiss
from scripts.discovery_lab.model_answers import ModelAnswers, prompt_sha256
from scripts.discovery_lab.storage import LabStore, encode_body, response_bytes, sanitize_headers, sanitize_url

logger = logging.getLogger("discovery_lab.exchanges")

# What a record of `<topic>/v2/` holds (`request.exchange`).
EXCHANGE_SEARCH = "search"  # POST of the Search API: a deferred submission, a synchronous search, Wordstat
EXCHANGE_POLL = "operation"  # GET of a deferred operation
EXCHANGE_VECTOR = "vector"  # POST textEmbedding of AI Studio
EXCHANGE_FETCH = "fetch"  # a page, a feed, a sitemap the fetcher of a run read

MODE_REPLAY = "replay"
MODE_DRY_RUN = "dry-run"
MODE_LIVE = "live"
# The session of a dry run is fixed, so the same dry run writes the same records.
DRY_RUN_SESSION = "dry-run"
# The pipeline the chat answers of a case are kept under (`model/`).
V2_PIPELINE = "v2"
_ASYNC_PATH = "/v2/web/searchAsync"

PostBytes = Callable[..., bytes]
GetBytes = Callable[..., bytes]


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def request_key(exchange: str, request: Mapping[str, Any]) -> str:
    """The sha256 a request is kept and found under: its exchange and what it asks, in one canonical form."""

    return hashlib.sha256(f"{exchange}\n{canonical_json(dict(request))}".encode()).hexdigest()


def search_request(url: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """What a request of the Search API asks: its path and its body, the folder taken out."""

    return {"path": urlsplit(url).path, "body": {name: value for name, value in body.items() if name != "folderId"}}


def vector_request(body: Mapping[str, Any]) -> dict[str, Any]:
    """What a request of `textEmbedding` asks: `emb://<folder>/<model>/latest` read as the model alone."""

    uri = str(body.get("modelUri") or "")
    model = uri.removeprefix("emb://").partition("/")[2].rpartition("/")[0] or uri
    return {"model": model, "dim": body.get("dim"), "text": body.get("text")}


def fetch_request(kind: str, url: str) -> dict[str, Any]:
    return {"kind": kind, "url": url}


def poll_key(submission: str, occurrence: int) -> str:
    """The key of the polls of one submission: the polls of its first occurrence are not those of its second."""

    return request_key(EXCHANGE_POLL, {"submission": submission, "occurrence": occurrence})


def provider_of(url: str) -> str:
    """Whose completion: DeepSeek, or Alice AI LLM Flash of AI Studio (`app/discovery/llm_client.py`)."""

    return "deepseek" if "deepseek" in url else "yandexai"


_TASKS: dict[str, str] = {}


def chat_task(system: str) -> str:
    """The task of a completion, by its system part: a prompt of the catalogue, else `chat`."""

    if not _TASKS:
        ensure_repo_app()
        from app.prompts.grades import CANDIDATE_GRADES, STORY_PAIRS
        from app.prompts.plan import QUERY_PLAN

        for spec in (QUERY_PLAN, CANDIDATE_GRADES, STORY_PAIRS):
            _TASKS[spec.system()] = spec.name
    return _TASKS.get(system, "chat")


def completion_bytes(text: str | None, *, usage: Mapping[str, Any], finish_reason: str, model: str) -> bytes:
    """An OpenAI-compatible completion around a kept text, for an answer recorded without its raw body."""

    body = {
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": finish_reason or "stop"}],
        "usage": dict(usage),
    }
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


# --- failures, as a record keeps them -----------------------------------------------------------


def failure_of(exc: BaseException) -> dict[str, Any]:
    """A failure of a transport as the product tells them apart: its class, and the status of an answer."""

    found: dict[str, Any] = {"type": type(exc).__name__}
    if isinstance(exc, HTTPError):
        found["status"] = exc.code
    return found


def failure_code(failure: Mapping[str, Any]) -> str:
    status = failure.get("status")
    return f"HTTP {status}" if status else str(failure.get("type") or "error")


def raise_failure(failure: Mapping[str, Any], url: str) -> None:
    """The recorded failure again, of the class the product reads (`_never_sent`, `_transient`, `_failure_code`)."""

    kind = str(failure.get("type") or "")
    if failure.get("status"):
        raise HTTPError(url, int(failure["status"]), "recorded answer", Message(), None)
    if kind == "URLError":
        raise URLError("recorded failure")
    if kind in ("TimeoutError", "timeout"):
        raise TimeoutError("recorded failure")
    if kind == "ConnectionResetError":
        raise ConnectionResetError("recorded failure")
    raise OSError(f"recorded failure: {kind or 'error'}")


# --- the recordings of a topic-day ---------------------------------------------------------------


class ExchangeIndex:
    """The exchanges a topic-day recorded, by exchange and key; each key's recordings handed out in order.

    Only the latest session counts: a case recorded again is the new one. A
    take past what was recorded is a miss, kept for the trace.
    """

    def __init__(self, records: Iterable[tuple[str, Mapping[str, Any]]]) -> None:
        kept = list(records)
        sessions = [str((record.get("request") or {}).get("session") or "") for _path, record in kept]
        self.session = sessions[-1] if sessions else None
        self._by_key: dict[tuple[str, str], list[tuple[str, Mapping[str, Any]]]] = {}
        for (path, record), session in zip(kept, sessions, strict=True):
            if session != self.session:
                continue
            request = record.get("request") or {}
            self._by_key.setdefault((str(request.get("exchange")), str(request.get("key"))), []).append((path, record))
        for items in self._by_key.values():
            items.sort(key=lambda item: int((item[1].get("request") or {}).get("occurrence") or 0))
        self._taken: Counter[tuple[str, str]] = Counter()
        self._lock = threading.Lock()
        self.used: list[str] = []
        self.misses: list[str] = []

    def take(self, exchange: str, key: str, what: str) -> tuple[str, Mapping[str, Any]] | None:
        with self._lock:
            number = self._taken[(exchange, key)]
            self._taken[(exchange, key)] += 1
            items = self._by_key.get((exchange, key), [])
            if number < len(items):
                path, record = items[number]
                self.used.append(path)
                return path, record
            self.misses.append(f"{exchange} {what} {key[:12]} #{number + 1}")
            return None


def _answer(record: Mapping[str, Any], url: str) -> bytes:
    """A recorded answer's bytes, or its recorded failure raised."""

    failure = (record.get("meta") or {}).get("failure")
    if isinstance(failure, Mapping):
        raise_failure(failure, url)
    return response_bytes(record)


# --- replay: the transports from the record --------------------------------------------------------


class ReplaySearch:
    """The Search API and its operations from the record: `SearchClient(post_bytes=..., get_bytes=...)`."""

    def __init__(self, exchanges: ExchangeIndex) -> None:
        self.exchanges = exchanges
        # The provider's id of an operation -> the key of its polls.
        self._polls: dict[str, str] = {}

    def post(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        request = search_request(url, json.loads(data.decode("utf-8")))
        key = request_key(EXCHANGE_SEARCH, request)
        found = self.exchanges.take(EXCHANGE_SEARCH, key, request["path"])
        if found is None:
            raise ReplayMiss(f"no recorded answer of the Search API for {request['path']} {key[:12]}")
        _path, record = found
        raw = _answer(record, url)
        if request["path"].endswith(_ASYNC_PATH):
            answer = json.loads(raw.decode("utf-8"))
            if isinstance(answer, dict) and isinstance(answer.get("id"), str):
                self._polls[answer["id"]] = poll_key(key, int((record.get("request") or {}).get("occurrence") or 1))
        return raw

    def get(self, url: str, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        operation = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
        key = self._polls.get(operation)
        found = self.exchanges.take(EXCHANGE_POLL, key, "operation") if key is not None else None
        if found is None:
            if key is None:
                self.exchanges.misses.append(f"{EXCHANGE_POLL} of an operation no submission named")
            raise ReplayMiss("no recorded poll of a deferred operation")
        return _answer(found[1], url)


class ReplayVectors:
    """`textEmbedding` from the record: `EmbeddingClient(post_bytes=...)`."""

    def __init__(self, exchanges: ExchangeIndex) -> None:
        self.exchanges = exchanges

    def __call__(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        key = request_key(EXCHANGE_VECTOR, vector_request(json.loads(data.decode("utf-8"))))
        found = self.exchanges.take(EXCHANGE_VECTOR, key, "vector")
        if found is None:
            raise ReplayMiss("no recorded vector")
        return _answer(found[1], url)


class ReplayChat:
    """`DiscoveryChat(post_bytes=...)` from the recorded answers: by the task, the provider and the hash of the prompt."""

    def __init__(self, answers: ModelAnswers, *, calls: list[dict[str, Any]], misses: list[str], pipeline: str = V2_PIPELINE) -> None:
        self.answers = answers
        self.calls = calls
        self.misses = misses
        self.pipeline = pipeline

    def __call__(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        body = json.loads(data.decode("utf-8"))
        system, user = str(body["messages"][0]["content"]), str(body["messages"][1]["content"])
        provider, task = provider_of(url), chat_task(system)
        digest = prompt_sha256(system, user)
        call: dict[str, Any] = {"task": task, "provider": provider, "prompt_sha256": digest, "record": None, "answered": False}
        self.calls.append(call)
        try:
            answer = self.answers.answer(
                pipeline=self.pipeline,
                task=task,
                provider=provider,
                model=str(body.get("model") or ""),
                system_prompt=system,
                user_prompt=user,
            )
        except ReplayMiss:
            self.misses.append(f"chat {task} {digest[:12]}")
            raise
        if answer.record is None:
            # A lenient replay: no answer, and the product takes its own way.
            self.misses.append(f"chat {task} {digest[:12]}")
            raise ReplayMiss(f"no recorded answer for {task}")
        call["record"] = answer.record
        if answer.raw is not None:
            call["answered"] = True
            return json.dumps(answer.raw, ensure_ascii=False).encode("utf-8")
        if answer.text is None:
            # The recording failed the same way: no completion then, none now.
            raise OSError(f"recorded failure: {answer.error or 'no answer'}")
        call["answered"] = True
        return completion_bytes(answer.text, usage=answer.usage, finish_reason=answer.finish_reason, model=answer.model)


class ReplayWeb:
    """The fetcher of a pass from the record: the run's questions first, as the fetcher asks them, then its answer.

    The topic (I-D4), the registers (I-D11) and level S are asked again, of
    the lab's service, before the record is read -- what they refuse was not
    recorded either (`RecordingWeb`).
    """

    def __init__(self, exchanges: ExchangeIndex, service: Any, monotonic: Callable[[], float]) -> None:
        ensure_repo_app()
        from app.discovery.fetcher import FetchLimits
        from app.discovery.policy.index import load_index

        self.exchanges = exchanges
        self.index = load_index(service.db)
        self.freshness = service.register_freshness
        self.limits = FetchLimits()
        self.clock = monotonic

    def fetch(self, url: str, *, kind: str, scope: Any, permit: Callable[[], str | None], validators: Any = None) -> Any:
        from app.discovery.fetcher import GATE_NETWORK, GATE_REGISTERS, GATE_TOPIC, REASON_CONNECT, REASON_REGISTERS_STALE, REASON_TOPIC, FetchError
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
        key = request_key(EXCHANGE_FETCH, fetch_request(kind, url))
        found = self.exchanges.take(EXCHANGE_FETCH, key, kind)
        if found is None:
            raise FetchError(REASON_CONNECT, gate=GATE_NETWORK)
        return fetch_result(url, found[1])


def fetch_result(url: str, record: Mapping[str, Any]) -> Any:
    """The fetcher's answer as it was recorded, or its `FetchError` raised."""

    from app.discovery.fetcher import FetchError, FetchResult

    failure = (record.get("meta") or {}).get("fetch_error")
    if isinstance(failure, Mapping):
        raise FetchError(
            str(failure.get("reason")),
            gate=failure.get("gate"),
            refs=tuple(failure.get("refs") or ()),
            status=failure.get("status"),
        )
    response = record.get("response") or {}
    return FetchResult(
        url=url,
        final_url=str(response.get("final_url") or url),
        status=int(response.get("status") or 0),
        headers=dict(response.get("headers") or {}),
        body=response_bytes(record),
        media_type=response.get("media_type"),
        charset=response.get("charset"),
        redirects=int(response.get("redirects") or 0),
        elapsed_ms=int(response.get("elapsed_ms") or 0),
        robots=response.get("robots"),
        restrictions=frozenset(response.get("restrictions") or ()),
        truncated=bool(response.get("truncated")),
    )


# --- recording: the transports that ask the outside and keep its answers --------------------------


class ExchangeSink:
    """Where a recording writes: a record an exchange under `<day>/<topic>/v2/`, a chat answer under `model/`.

    Every exchange is numbered in its key's order (`occurrence`) and stamped
    with the session. A record the store refuses -- it holds a lab secret --
    is not written; the case is failed afterwards (`errors`), never silently.
    """

    def __init__(
        self,
        store: LabStore,
        *,
        day: str,
        topic_id: str,
        session: str,
        secrets: Sequence[str] = (),
        live: bool = False,
        client: str = "fixture",
    ) -> None:
        self.store = store
        self.day = day
        self.topic_id = topic_id
        self.session = session
        self.secrets = tuple(secrets)
        self.live = live
        self.client = client
        self.errors: list[str] = []
        self.written = 0
        self._occurrences: Counter[tuple[str, str]] = Counter()
        self._lock = threading.Lock()

    def occurrence(self, exchange: str, key: str) -> int:
        with self._lock:
            self._occurrences[(exchange, key)] += 1
            return self._occurrences[(exchange, key)]

    def _moment(self) -> str | None:
        # A dry run stamps the nominal moment of the day, so it writes the same bytes every time.
        return iso_utc(datetime.now(UTC) if self.live else recording_moment(self.day))

    def _write(self, record: dict[str, Any]) -> None:
        try:
            ref = self.store.write_record(record, secrets=self.secrets)
        except LabError as exc:
            with self._lock:
                self.errors.append(f"{record['channel']}: {exc}")
            logger.error("a record of the case was not written: %s", exc)
            return
        with self._lock:
            self.written += int(ref.written)

    def exchange(
        self,
        exchange: str,
        key: str,
        request: Mapping[str, Any],
        *,
        response: Mapping[str, Any] | None,
        meta: Mapping[str, Any] | None = None,
        error: str | None = None,
        elapsed_ms: int = 0,
        occurrence: int | None = None,
    ) -> None:
        moment = self._moment()
        self._write(
            {
                "day": self.day,
                "topic_id": self.topic_id,
                "channel": EXCHANGE_DIR,
                "request": {
                    "exchange": exchange,
                    "key": key,
                    "occurrence": occurrence if occurrence is not None else self.occurrence(exchange, key),
                    "session": self.session,
                    **dict(request),
                },
                "response": dict(response or {"status": None, **encode_body(b"")}),
                "error": error,
                "started_at": moment,
                "finished_at": moment,
                "elapsed_ms": elapsed_ms if self.live else 0,
                "cost": {"rub": 0.0, "category": "other", "priced_by": "ledger"},
                "meta": dict(meta or {}),
            }
        )

    def model(
        self,
        *,
        task: str,
        provider: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        raw: Mapping[str, Any] | None,
        text: str | None,
        usage: Mapping[str, Any],
        finish_reason: str,
        error: str | None,
        elapsed_ms: int,
    ) -> str | None:
        moment = self._moment()
        record = {
            "day": self.day,
            "topic_id": self.topic_id,
            "channel": MODEL_DIR,
            "request": {
                "pipeline": V2_PIPELINE,
                "task": task,
                "provider": provider,
                "model": model,
                "client": self.client,
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "prompt_sha256": prompt_sha256(system_prompt, user_prompt),
                "session": self.session,
            },
            "response": {"text": text, "usage": dict(usage), "finish_reason": finish_reason, "raw": dict(raw) if raw else None},
            "error": error,
            "started_at": moment,
            "finished_at": moment,
            "elapsed_ms": elapsed_ms if self.live else 0,
            # Priced by the product's ledger when the case runs (`pipelines/v2.py`), never here.
            "cost": {"rub": 0.0, "category": "llm", "priced_by": "ledger"},
            "meta": {},
        }
        self._write(record)
        return record["request"]["prompt_sha256"]


def _timed(call: Callable[[], bytes]) -> tuple[bytes | None, BaseException | None, int]:
    began = time.perf_counter()
    try:
        return call(), None, int((time.perf_counter() - began) * 1000)
    except Exception as exc:  # noqa: BLE001 - a failed exchange is recorded, then raised again
        return None, exc, int((time.perf_counter() - began) * 1000)


class RecordingSearch:
    """The Search API through `post`/`get` -- the live transport or the fixture's -- every exchange kept."""

    def __init__(self, post: PostBytes, get: GetBytes, sink: ExchangeSink) -> None:
        self._post = post
        self._get = get
        self.sink = sink
        self._polls: dict[str, str] = {}
        self._numbers: Counter[str] = Counter()

    def post(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        request = search_request(url, json.loads(data.decode("utf-8")))
        key = request_key(EXCHANGE_SEARCH, request)
        occurrence = self.sink.occurrence(EXCHANGE_SEARCH, key)
        raw, error, elapsed = _timed(lambda: self._post(url, data, max_bytes=max_bytes, timeout=timeout, headers=headers))
        self._keep(EXCHANGE_SEARCH, key, request, raw, error, elapsed, occurrence=occurrence)
        if error is not None:
            raise error
        assert raw is not None
        if request["path"].endswith(_ASYNC_PATH):
            try:
                answer = json.loads(raw.decode("utf-8"))
            except ValueError:
                answer = None
            if isinstance(answer, dict) and isinstance(answer.get("id"), str):
                self._polls[answer["id"]] = poll_key(key, occurrence)
        return raw

    def get(self, url: str, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        operation = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
        key = self._polls.get(operation)
        raw, error, elapsed = _timed(lambda: self._get(url, max_bytes=max_bytes, timeout=timeout, headers=headers))
        if key is not None:
            self._numbers[key] += 1
            self._keep(EXCHANGE_POLL, key, {"poll": self._numbers[key]}, raw, error, elapsed)
        if error is not None:
            raise error
        assert raw is not None
        return raw

    def _keep(
        self,
        exchange: str,
        key: str,
        request: Mapping[str, Any],
        raw: bytes | None,
        error: BaseException | None,
        elapsed: int,
        *,
        occurrence: int | None = None,
    ) -> None:
        failure = failure_of(error) if error is not None else None
        self.sink.exchange(
            exchange,
            key,
            request,
            response={"status": None if raw is None else 200, **encode_body(raw or b"")},
            meta={"failure": failure} if failure else None,
            error=failure_code(failure) if failure else None,
            elapsed_ms=elapsed,
            occurrence=occurrence,
        )


class RecordingVectors:
    """`textEmbedding` through the live transport or the fixture's, every vector kept by its text."""

    def __init__(self, post: PostBytes, sink: ExchangeSink) -> None:
        self._post = post
        self.sink = sink

    def __call__(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        request = vector_request(json.loads(data.decode("utf-8")))
        key = request_key(EXCHANGE_VECTOR, request)
        occurrence = self.sink.occurrence(EXCHANGE_VECTOR, key)
        raw, error, elapsed = _timed(lambda: self._post(url, data, max_bytes=max_bytes, timeout=timeout, headers=headers))
        failure = failure_of(error) if error is not None else None
        self.sink.exchange(
            EXCHANGE_VECTOR,
            key,
            request,
            response={"status": None if raw is None else 200, **encode_body(raw or b"")},
            meta={"failure": failure} if failure else None,
            error=failure_code(failure) if failure else None,
            elapsed_ms=elapsed,
            occurrence=occurrence,
        )
        if error is not None:
            raise error
        assert raw is not None
        return raw


class RecordingChat:
    """`DiscoveryChat.post_bytes` through the live transport or the fixture model, every answer kept under `model/`."""

    def __init__(self, post: PostBytes, sink: ExchangeSink, *, calls: list[dict[str, Any]]) -> None:
        self._post = post
        self.sink = sink
        self.calls = calls

    def __call__(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        ensure_repo_app()
        from app.content_generation import extract_chat_completion
        from app.discovery.llm_client import bare_model_id

        body = json.loads(data.decode("utf-8"))
        system, user = str(body["messages"][0]["content"]), str(body["messages"][1]["content"])
        provider, task = provider_of(url), chat_task(system)
        raw, error, elapsed = _timed(lambda: self._post(url, data, max_bytes=max_bytes, timeout=timeout, headers=headers))
        answer: Any = None
        if raw is not None:
            try:
                answer = json.loads(raw.decode("utf-8"))
            except ValueError:
                answer = None
        extract = extract_chat_completion(answer if isinstance(answer, dict) else None, provider=provider)
        usage = answer.get("usage") if isinstance(answer, dict) and isinstance(answer.get("usage"), dict) else {}
        digest = self.sink.model(
            task=task,
            provider=provider,
            model=bare_model_id(str(body.get("model") or "")),
            system_prompt=system,
            user_prompt=user,
            raw=answer if isinstance(answer, dict) else None,
            text=extract.text,
            usage=usage,
            finish_reason=extract.finish_reason,
            error=failure_code(failure_of(error)) if error is not None else None,
            elapsed_ms=elapsed,
        )
        self.calls.append({"task": task, "provider": provider, "prompt_sha256": digest, "record": None, "answered": raw is not None})
        if error is not None:
            raise error
        assert raw is not None
        return raw


class RecordingWeb:
    """A fetcher of a pass -- the live one, or the fixture's -- whose answers are kept by kind and address.

    What the run's own questions refuse (the topic, the registers, level S)
    is not kept: the replay asks them again before it reads the record.
    """

    def __init__(self, fetcher: Any, sink: ExchangeSink) -> None:
        self.fetcher = fetcher
        self.sink = sink
        self.index = fetcher.index
        self.freshness = fetcher.freshness
        self.limits = fetcher.limits
        self.clock = fetcher.clock

    def fetch(self, url: str, *, kind: str, scope: Any, permit: Callable[[], str | None], validators: Any = None) -> Any:
        from app.discovery.fetcher import GATE_REGISTERS, GATE_TOPIC, POLICY_REASONS, FetchError
        from app.discovery.policy.source_level import S

        key = request_key(EXCHANGE_FETCH, fetch_request(kind, url))
        request = {"kind": kind, "url": sanitize_url(url)}
        try:
            result = self.fetcher.fetch(url, kind=kind, scope=scope, permit=permit, validators=validators)
        except FetchError as error:
            if error.gate not in (GATE_TOPIC, GATE_REGISTERS, S) and error.reason not in POLICY_REASONS:
                failure = {"reason": error.reason, "gate": error.gate, "refs": list(error.refs), "status": error.status}
                self.sink.exchange(
                    EXCHANGE_FETCH, key, request, response={"status": error.status, **encode_body(b"")},
                    meta={"fetch_error": failure}, error=error.reason,
                )
            raise
        self.sink.exchange(
            EXCHANGE_FETCH,
            key,
            request,
            response={
                "status": result.status,
                "final_url": result.final_url,
                "headers": sanitize_headers(result.headers),
                "media_type": result.media_type,
                "charset": result.charset,
                "redirects": result.redirects,
                "elapsed_ms": result.elapsed_ms,
                "robots": result.robots,
                "restrictions": sorted(result.restrictions),
                "truncated": result.truncated,
                **encode_body(result.body),
            },
            elapsed_ms=result.elapsed_ms,
        )
        return result


# --- the transports of a case ----------------------------------------------------------------------


@dataclass
class Transports:
    """What a case of v2 reaches the outside through, and what it noted of it.

    `web(service, monotonic, now)` makes the fetcher of one pass of the run's
    fetches; `keys` are the case's settings -- the lab's keys of `.env.lab`
    when it is live, words that open nothing otherwise; `pause(seconds)` waits
    for the outside between two polls of a deferred operation (a live case
    alone); `calls` -- every chat call: its task, its provider, the hash of its
    prompt, its record; `misses` -- what a replay was asked and had not;
    `errors` -- records a recording could not write.
    """

    mode: str
    chat: PostBytes
    search_post: PostBytes
    search_get: GetBytes
    vectors: PostBytes
    web: Callable[[Any, Callable[[], float], Callable[[], datetime]], Any]
    keys: tuple[str, str, str] = ("lab-offline", "lab-offline", "lab-offline")
    pause: Callable[[float], None] = lambda _seconds: None
    calls: list[dict[str, Any]] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    used: Callable[[], int] = lambda: 0
    session: str | None = None


def replay_transports(exchanges: Iterable[tuple[str, Mapping[str, Any]]], answers: ModelAnswers) -> Transports:
    """The transports of a replay: every answer from the topic-day's records, nothing from the outside."""

    index = ExchangeIndex(exchanges)
    search = ReplaySearch(index)
    transports = Transports(
        mode=MODE_REPLAY,
        chat=lambda *_args, **_kwargs: b"",
        search_post=search.post,
        search_get=search.get,
        vectors=ReplayVectors(index),
        web=lambda service, monotonic, _now: ReplayWeb(index, service, monotonic),
        misses=index.misses,
        used=lambda: len(index.used),
        session=index.session,
    )
    transports.chat = ReplayChat(answers, calls=transports.calls, misses=index.misses)
    return transports


@dataclass(frozen=True)
class Outside:
    """What a recording asks: the live transports of the product, or the fixture world of a dry run."""

    chat: PostBytes
    search_post: PostBytes
    search_get: GetBytes
    vectors: PostBytes
    # (service, monotonic, wall clock) -> a fetcher of one pass.
    web: Callable[[Any, Callable[[], float], Callable[[], datetime]], Any]
    keys: tuple[str, str, str]
    pause: Callable[[float], None] = lambda _seconds: None


def recording_transports(outside: Outside, sink: ExchangeSink, *, mode: str) -> Transports:
    """The transports of a recording: each exchange with the outside kept in the topic-day's records."""

    search = RecordingSearch(outside.search_post, outside.search_get, sink)
    transports = Transports(
        mode=mode,
        chat=lambda *_args, **_kwargs: b"",
        search_post=search.post,
        search_get=search.get,
        vectors=RecordingVectors(outside.vectors, sink),
        web=lambda service, monotonic, now: RecordingWeb(outside.web(service, monotonic, now), sink),
        keys=outside.keys,
        pause=outside.pause,
        errors=sink.errors,
        used=lambda: sink.written,
        session=sink.session,
    )
    transports.chat = RecordingChat(outside.chat, sink, calls=transports.calls)
    return transports
