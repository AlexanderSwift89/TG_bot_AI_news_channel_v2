"""The vectors of Discovery v2 (step DS-3.1): AI Studio `textEmbedding`, the shared cache, the ledger in batches.

What the plan asks (`docs/discovery/stage2/plan.md`, step 3.1, R-D28, U-8,
ADR-D04 item 6): a text met again is not paid for again -- a second time, no
request; a ledger row at least every 50 requests, each with the payer of the
open paid context; the payer reaches the tasks of the pool (`copy_context`);
no context or no rate -- nothing sent. And what the client promises beside:
the request as the proto has it, 256 values checked, two more tries at most,
eight a second, the breaker, the turn's time, the version of the model, the
owners' facets kept out of the shared file, the terms of three and thirty
days, and GigaChat off until it has a price and never for a restricted topic.

The provider is a fake that answers from memory and records every call, its
thread and the locks held at it; no socket is opened (`tests/conftest.py`).
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError

import pytest

from app.config import Settings
from app.db import Database, lock_state
from app.discovery import embeddings as emb
from app.discovery import modes
from app.discovery.paid import discovery_billing
from app.discovery.store import SELECTED_VECTOR_DAYS, VECTOR_DAYS, encode_vector, text_digest
from app.service import AINewsService
from app.usage_pricing import MICRO, Rate, units_for
from app.usage_rate_sync import validate_rate_fields
from app.usage_tracking import usage_owner
from tests._topic_policy import add_moderator, discovery_service

NOW = datetime(2026, 10, 13, 3, 0, 0)
RUN = "8a1d3c5e-7f9b-4d2a-8c6e-1b3d5f7a9c0e"
KEY = "test-yandex-key-0000"
FOLDER = "b1gtestfolder000"
VERSION = "30.09.2026"
GIGACHAT_KEY = "test-gigachat-authorization-key"


# --- the provider, from memory --------------------------------------------------------------------


def values_of(text: str, dims: int = emb.DIMS) -> list[float]:
    """A vector of a text, the same every time: invented, never a model's."""

    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return [(digest[index % 32] - 127.5) / 128.0 + index / (10.0 * dims) for index in range(dims)]


def text_embedding(text: str, *, dims: int = emb.DIMS, version: str = VERSION, tokens: int | None = None) -> bytes:
    """An answer of `textEmbedding` as the REST reference prints it: the count of tokens a string."""

    answer: dict[str, Any] = {"embedding": values_of(text, dims), "modelVersion": version}
    answer["numTokens"] = str(tokens if tokens is not None else len(text.split()) + 3)
    return json.dumps(answer).encode("utf-8")


def http_error(code: int) -> HTTPError:
    return HTTPError(emb.EMBEDDING_URL, code, "error", None, None)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Call:
    url: str
    body: Any
    headers: dict[str, str]
    max_bytes: int
    timeout: float
    thread: str
    locks: tuple[bool, bool, bool]


class FakeProvider:
    """AI Studio and GigaChat API: scripted answers by text, otherwise a vector of the text; every call recorded."""

    def __init__(self, service: AINewsService) -> None:
        self.service = service
        self.version = VERSION
        self.calls: list[Call] = []
        self._lock = threading.Lock()
        self._script: dict[str, list[bytes | BaseException]] = {}
        self.oauth: list[bytes | BaseException] = []

    def script(self, text: str, *answers: bytes | BaseException) -> None:
        self._script.setdefault(text, []).extend(answers)

    def _locks(self) -> tuple[bool, bool, bool]:
        return (
            self.service.db.lock._is_owned(),
            self.service.generation_lock._is_owned(),
            getattr(lock_state, "store_holds", 0) > 0,
        )

    def post(self, url: str, data: bytes, *, max_bytes: int, timeout: float, headers: dict[str, str]) -> bytes:
        try:
            body: Any = json.loads(data.decode("utf-8"))
        except ValueError:
            body = data.decode("utf-8")
        call = Call(url, body, dict(headers), max_bytes, timeout, threading.current_thread().name, self._locks())
        with self._lock:
            self.calls.append(call)
            if url.endswith("/oauth"):
                answer: bytes | BaseException | None = self.oauth.pop(0) if self.oauth else None
            elif url.endswith("/embeddings"):
                answer = None
            else:
                queued = self._script.get(body["text"])
                answer = queued.pop(0) if queued else None
        if isinstance(answer, BaseException):
            raise answer
        if answer is not None:
            return answer
        if url.endswith("/oauth"):
            return json.dumps({"access_token": "giga-bearer-1", "expires_at": 4_102_444_800_000}).encode()
        if url.endswith("/embeddings"):
            data_items = [
                {"object": "embedding", "embedding": values_of(text, emb.GIGACHAT_DIMS), "index": index,
                 "usage": {"prompt_tokens": len(text.split()) + 1}}
                for index, text in enumerate(body["input"])
            ]
            return json.dumps({"object": "list", "data": data_items, "model": body["model"]}).encode()
        return text_embedding(body["text"], dims=int(body.get("dim", emb.DIMS)), version=self.version)

    def sent(self, kind: str = "embedding") -> list[Call]:
        with self._lock:
            calls = list(self.calls)
        if kind == "oauth":
            return [call for call in calls if call.url.endswith("/oauth")]
        if kind == "gigachat":
            return [call for call in calls if call.url.endswith("/embeddings")]
        return [call for call in calls if call.url.endswith("/textEmbedding")]


class Clocks:
    """The wall clock of the rows, and a monotonic one that stands still unless moved; sleeps are recorded."""

    def __init__(self) -> None:
        self.now = NOW
        self.mono = 1_000.0
        self.slept: list[float] = []
        self._lock = threading.Lock()

    def clock(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.mono

    def sleep(self, seconds: float) -> None:
        with self._lock:
            self.slept.append(seconds)


@dataclass
class World:
    service: AINewsService
    owner: str
    admin: str
    api: FakeProvider
    clocks: Clocks
    client: emb.EmbeddingClient

    def billing(self, *, payer: str | None = None):
        """The paid context of a step of a shadow run: the platform pays (plan §2.6)."""

        return discovery_billing(self.service, self.owner, payer=payer or self.admin, budget=False)

    def rebuild(self, **options: Any) -> emb.EmbeddingClient:
        """The client of a new process over the same files: a restart."""

        self.client = emb.EmbeddingClient(
            self.service,
            post_bytes=self.api.post,
            clock=self.clocks.clock,
            monotonic=self.clocks.monotonic,
            sleep=self.clocks.sleep,
            **options,
        )
        self.service.embeddings = self.client
        return self.client

    def embed(self, texts: list[str], *, kind: str = emb.KIND_DOC, owner: str | None = None, **options: Any) -> emb.Embeddings:
        """`texts` embedded within the paid context of the run, under its owner on the ledger."""

        with self.billing(), usage_owner("discovery_run", RUN):
            call = self.client.embed_queries if kind == emb.KIND_QUERY else self.client.embed_documents
            return call(texts, owner=owner or self.owner, **options)


def _world(settings: Settings, *, workers: int = emb.WORKERS, **overrides: Any) -> World:
    service = discovery_service(settings, gigachat_api_key=GIGACHAT_KEY, **overrides)
    owner = add_moderator(service)
    modes.store_switch(service, True, by="test")
    modes.store_mode(service, owner, modes.MODE_SHADOW, by="test")
    world = World(service, owner, str(service.admin_account_id), FakeProvider(service), Clocks(), service.embeddings)
    world.rebuild(workers=workers)
    return world


def _rows(service: AINewsService) -> list[dict[str, Any]]:
    rows = service.db.conn.execute(
        "SELECT account_id, owner_kind, owner_id, kind, category, provider, model, status, input_tokens, cost_micros, "
        "raw_usage_json, error FROM generation_usage WHERE kind = 'embedding' ORDER BY id"
    ).fetchall()
    return [{**dict(row), "raw": json.loads(row["raw_usage_json"] or "{}")} for row in rows]


def _kept(service: AINewsService) -> dict[str, dict[str, Any]]:
    store = service.discovery_store
    assert store is not None
    with store.lock:
        rows = store.conn.execute("SELECT sha256, model, dims, model_version, keep_until FROM embeddings").fetchall()
    return {row["sha256"]: dict(row) for row in rows}


def texts(count: int, prefix: str = "Новость") -> list[str]:
    return [f"{prefix} номер {index}. Лид о событии {index} в городе." for index in range(count)]


# --- the request ------------------------------------------------------------------------------------


def test_a_text_is_one_request_as_the_proto_has_it(settings: Settings) -> None:
    world = _world(settings)
    text = "Банк повысил ставку. Лид материала о решении совета директоров."

    result = world.embed([text])

    [call] = world.api.sent()
    assert call.url == "https://llm.api.cloud.yandex.net/foundationModels/v1/textEmbedding"
    assert call.body == {"modelUri": f"emb://{FOLDER}/text-embeddings-v2-doc/latest", "text": text, "dim": "256"}
    assert call.headers["Authorization"] == f"Api-Key {KEY}"
    # The service takes the folder of the account; the folder is in the URI alone.
    assert not any(name.lower() in {"x-folder-id", "openai-project"} for name in call.headers)
    assert (call.max_bytes, call.timeout) == (emb.ANSWER_MAX_BYTES, emb.TIMEOUT_SECONDS)
    assert call.locks == (False, False, False)
    [vector] = result.vectors
    assert vector.status == emb.EMBEDDED and vector.sha256 == text_digest(text)
    assert vector.series == ("yandexai", "text-embeddings-v2-doc", 256, VERSION)
    assert vector.values == pytest.approx(values_of(text), abs=1e-6)
    assert result.requests == 1 and result.ledger_rows == 1


def test_the_older_model_is_sent_no_dim_and_every_answer_is_checked_for_256_values(settings: Settings) -> None:
    world = _world(settings, workers=1)
    emb.store_choice(world.service.db, {"doc_model": "text-search-doc", "query_model": "text-search-query"}, by="test")
    world.api.script("короткий", text_embedding("короткий", dims=255))

    result = world.embed(["длинный текст новости", "короткий"])

    bodies = [call.body for call in world.api.sent()]
    assert [body.get("dim") for body in bodies] == [None, None]
    assert all(body["modelUri"].endswith("/text-search-doc/latest") for body in bodies)
    good, short = result.vectors
    assert good.status == emb.EMBEDDED and len(good.values or ()) == 256
    assert (short.status, short.reason, short.values) == (emb.FAILED, emb.REASON_DIMS, None)
    # A vector of another length is never kept -- but its request was answered, and billed.
    assert set(_kept(world.service)) == {good.sha256}
    [row] = _rows(world.service)
    assert (row["status"], row["raw"]["requests"], row["raw"]["failed"]) == ("ok", 2, 0)


def test_the_input_of_a_candidate_is_its_title_and_lead_and_the_same_words_are_the_same_key() -> None:
    lead = "Лид " + "очень длинный " * 60
    text = emb.document_text("  Заголовок   новости ", lead)
    assert text.startswith("Заголовок новости. Лид очень длинный")
    assert len(text) == len("Заголовок новости. ") + 600
    assert emb.document_text("Вопрос?", "Ответ.") == "Вопрос? Ответ."
    assert emb.document_text(None, "Только лид.") == "Только лид."
    assert emb.prepare_text("Слово\tи слово\n​ещё") == "Слово и слово ещё"
    assert text_digest(emb.prepare_text("a  b")) == text_digest(emb.prepare_text("a b"))
    assert len(emb.prepare_text("я" * 5000)) == emb.INPUT_MAX_CHARS


# --- the cache ----------------------------------------------------------------------------------------


def test_a_second_time_nothing_is_sent_whichever_owner_asks(settings: Settings) -> None:
    world = _world(settings)
    batch = texts(3)

    first = world.embed(batch)
    assert len(world.api.sent()) == 3

    second = world.embed(list(reversed(batch)))
    other = add_moderator(world.service, "editor.other")
    modes.store_mode(world.service, other, modes.MODE_SHADOW, by="test")
    with discovery_billing(world.service, other, payer=world.admin, budget=False):
        third = world.client.embed_documents(batch, owner=other)

    assert len(world.api.sent()) == 3, "a text met again is not paid for again"
    assert [vector.status for vector in second.vectors + third.vectors] == [emb.CACHED] * 6
    assert [vector.values for vector in reversed(second.vectors)] == [vector.values for vector in first.vectors]
    assert second.requests == third.requests == 0 and second.ledger_rows == third.ledger_rows == 0
    assert len(_rows(world.service)) == 1


def test_one_text_twice_in_a_call_is_one_request(settings: Settings) -> None:
    world = _world(settings)
    result = world.embed(["одно и то же", "одно  и то же", "другое", ""])
    assert len(world.api.sent()) == 2
    assert [vector.status for vector in result.vectors] == [emb.EMBEDDED, emb.EMBEDDED, emb.EMBEDDED, emb.FAILED]
    assert result.vectors[0].values == result.vectors[1].values
    assert result.vectors[3].reason == emb.REASON_EMPTY


def test_a_vector_reads_only_within_its_term_and_a_row_that_does_not_read_is_dropped(settings: Settings) -> None:
    world = _world(settings)
    store = world.service.discovery_store
    assert store is not None
    store.put_vectors("yandexai", "text-embeddings-v2-doc", 256, [("fresh", [0.5] * 256, "v"), ("old", [0.25] * 256, "v")], now=NOW)
    with store.lock:
        store.conn.execute("UPDATE embeddings SET keep_until = ? WHERE sha256 = 'old'", ((NOW - timedelta(seconds=1)).isoformat(),))
        store.conn.execute(
            "INSERT INTO embeddings(provider, model, dims, sha256, vector, created_at, keep_until) VALUES"
            "('yandexai', 'text-embeddings-v2-doc', 256, 'broken', ?, ?, ?)",
            (b"\x00" * 100, NOW.isoformat(), (NOW + timedelta(days=1)).isoformat()),
        )
        store.conn.commit()

    found = store.vectors("yandexai", "text-embeddings-v2-doc", 256, ["fresh", "old", "broken", "absent"], now=NOW)

    assert set(found) == {"fresh"} and found["fresh"].values == (0.5,) * 256
    assert "broken" not in _kept(world.service)
    assert store.vectors("yandexai", "text-embeddings-v2-doc", 128, ["fresh"], now=NOW) == {}
    with pytest.raises(ValueError, match="256"):
        store.put_vectors("yandexai", "text-embeddings-v2-doc", 256, [("short", [0.1] * 255, None)], now=NOW)
    assert len(encode_vector([0.0] * 256)) == 1024


def test_three_days_from_the_last_use_and_thirty_for_the_selected_by_the_jobs_retention(settings: Settings) -> None:
    world = _world(settings)
    kept, selected = world.embed(["кандидат дня", "выбранный кандидат"]).vectors
    rows = _kept(world.service)
    assert rows[kept.sha256]["keep_until"] == (NOW + timedelta(days=VECTOR_DAYS)).isoformat()

    assert world.client.keep_selected([selected]) == 1
    assert _kept(world.service)[selected.sha256]["keep_until"] == (NOW + timedelta(days=SELECTED_VECTOR_DAYS)).isoformat()

    # Used again two days later: three days more from then, and a selected one's thirty never shortened.
    world.clocks.now = NOW + timedelta(days=2)
    assert [vector.status for vector in world.embed(["кандидат дня", "выбранный кандидат"]).vectors] == [emb.CACHED] * 2
    rows = _kept(world.service)
    assert rows[kept.sha256]["keep_until"] == (NOW + timedelta(days=2 + VECTOR_DAYS)).isoformat()
    assert rows[selected.sha256]["keep_until"] == (NOW + timedelta(days=SELECTED_VECTOR_DAYS)).isoformat()

    # The job's retention (plan §2.3): six days after the first use the candidate's vector is gone.
    job = world.service.discovery_job
    job.clock = lambda: NOW + timedelta(days=6)
    counts = job.run_retention(job.monotonic() + 60)
    assert counts is not None and counts["store.embeddings"] == 1
    assert set(_kept(world.service)) == {selected.sha256}


# --- the ledger ------------------------------------------------------------------------------------------


def test_a_ledger_row_at_least_every_fifty_requests_with_the_payer_and_the_run(settings: Settings) -> None:
    world = _world(settings)
    batch = texts(120)

    result = world.embed(batch)

    rows = _rows(world.service)
    assert [row["raw"]["requests"] for row in rows] == [50, 50, 20]
    assert all(row["raw"]["failed"] == 0 for row in rows)
    assert sum(row["input_tokens"] for row in rows) == sum(len(text.split()) + 3 for text in batch) == result.tokens
    assert {(row["account_id"], row["owner_kind"], row["owner_id"]) for row in rows} == {(world.admin, "discovery_run", RUN)}
    # The bare model id (U-8), the category of embeddings, a price for every row (I-D8).
    assert {(row["provider"], row["model"], row["category"]) for row in rows} == {("yandexai", "text-embeddings-v2-doc", "embedding")}
    # 10.10 roubles a million tokens, rounded half to even as the ledger does.
    assert [row["cost_micros"] for row in rows] == [
        int((Decimal(row["input_tokens"]) * Decimal("10.10")).to_integral_value(ROUND_HALF_EVEN)) for row in rows
    ]
    assert world.service.db.usage_unpriced_count("2026-10-01", "2026-10-31") == 0
    assert result.requests == 120 and result.ledger_rows == 3


def test_the_retries_are_counted_and_never_more_than_two(settings: Settings) -> None:
    world = _world(settings, workers=1)
    world.api.script("второй раз", http_error(429), http_error(503))
    world.api.script("никогда", http_error(503), URLError("connection refused"), http_error(502))
    world.api.script("неверный запрос", http_error(400))

    result = world.embed(["второй раз", "никогда", "неверный запрос"])

    assert [vector.status for vector in result.vectors] == [emb.EMBEDDED, emb.FAILED, emb.FAILED]
    assert [vector.reason for vector in result.vectors] == [None, "HTTP 502", "HTTP 400"]
    assert len(world.api.sent()) == 3 + 3 + 1, "two more tries at most, and none for a request the provider refused"
    assert world.clocks.slept.count(emb.RETRY_PAUSES[0]) == 2 and world.clocks.slept.count(emb.RETRY_PAUSES[1]) == 2
    [row] = _rows(world.service)
    assert (row["status"], row["raw"]["requests"], row["raw"]["failed"]) == ("ok", 7, 6)
    assert row["input_tokens"] == len("второй раз".split()) + 3


def test_a_row_never_passes_fifty_requests_with_the_retries(settings: Settings) -> None:
    world = _world(settings, workers=1)
    batch = texts(50)
    world.api.script(batch[-1], http_error(503))

    world.embed(batch)

    assert [row["raw"]["requests"] for row in _rows(world.service)] == [49, 2]


def test_a_batch_without_an_answer_is_a_failed_row_without_a_price(settings: Settings) -> None:
    world = _world(settings, workers=1)
    world.api.script(texts(1)[0], http_error(500), http_error(500), http_error(500))

    world.embed(texts(1))

    [row] = _rows(world.service)
    assert (row["status"], row["cost_micros"], row["input_tokens"], row["error"]) == ("failed", None, None, "HTTP 500")
    assert row["raw"] == {"requests": 3, "failed": 3}
    assert world.service.db.usage_unpriced_count("2026-10-01", "2026-10-31") == 0


@pytest.mark.parametrize("mode", [modes.MODE_SHADOW, modes.MODE_LIVE])
def test_copy_context_the_payer_reaches_the_tasks_of_the_pool(settings: Settings, mode: str) -> None:
    """A pool thread inherits nothing (risk R2): without the copy of the
    caller's context `require_billing` would find no paid context there, and a
    row would lose its payer. In the shadow the platform pays, in `live` the
    owner -- whoever the open context names."""

    world = _world(settings, discovery_live_enabled=True)
    modes.store_mode(world.service, world.owner, mode, by="test")
    payer = world.admin if mode == modes.MODE_SHADOW else world.owner

    with world.billing(payer=payer), usage_owner("discovery_run", RUN):
        result = world.client.embed_documents(texts(12), owner=world.owner)

    calls = world.api.sent()
    assert len(calls) == 12 and {vector.status for vector in result.vectors} == {emb.EMBEDDED}
    assert all(call.thread.startswith("discovery-embed") for call in calls)
    assert {call.locks for call in calls} == {(False, False, False)}
    assert {row["account_id"] for row in _rows(world.service)} == {payer}


def test_without_the_copy_of_the_context_a_task_of_the_pool_is_refused(settings: Settings, monkeypatch) -> None:
    """The trap itself: a bare `submit` hands the pool thread no context, and
    the guard of the paid call refuses it there -- nothing is sent, nothing booked."""

    world = _world(settings)
    monkeypatch.setattr(emb.paid, "submit_in_context", lambda executor, fn, *args: executor.submit(fn, *args))

    with pytest.raises(RuntimeError, match="no paid context"):
        world.embed(texts(3))

    assert world.api.sent() == [] and _rows(world.service) == []


# --- refusals ---------------------------------------------------------------------------------------------


def test_without_a_rate_nothing_is_sent(settings: Settings) -> None:
    world = _world(settings)
    emb.store_choice(world.service.db, {"doc_model": "text-embeddings-v9-doc"}, by="test")

    with pytest.raises(RuntimeError, match="do not price yandexai/text-embeddings-v9-doc"):
        world.embed(texts(2))

    assert world.api.sent() == [] and _rows(world.service) == [] and _kept(world.service) == {}


def test_without_a_paid_context_nothing_is_sent(settings: Settings) -> None:
    world = _world(settings)
    with pytest.raises(RuntimeError, match="no paid context"):
        world.client.embed_documents(texts(2), owner=world.owner)
    assert world.api.sent() == []


@pytest.mark.parametrize("held", ["db.lock", "the search file's lock"])
def test_under_a_lock_nothing_is_sent(settings: Settings, held: str) -> None:
    world = _world(settings)
    store = world.service.discovery_store
    assert store is not None
    lock = world.service.db.lock if held == "db.lock" else store.lock
    with world.billing():
        with lock, pytest.raises(RuntimeError, match=held):
            world.client.embed_documents(texts(2), owner=world.owner)
    assert world.api.sent() == []


def test_an_owner_whose_mode_is_off_gets_nothing_sent(settings: Settings) -> None:
    world = _world(settings)
    with world.billing():
        modes.store_mode(world.service, world.owner, modes.MODE_OFF, by="test")
        with pytest.raises(modes.DiscoveryOff):
            world.client.embed_documents(texts(2), owner=world.owner)
    assert world.api.sent() == []


def test_without_the_key_the_cache_still_answers_and_nothing_is_sent(settings: Settings) -> None:
    world = _world(settings)
    world.embed(texts(1))
    world.service.settings = world.service.settings.model_copy(update={"discovery_yandex_api_key": ""})

    result = world.embed(texts(2))

    assert [vector.status for vector in result.vectors] == [emb.CACHED, emb.FAILED]
    assert result.vectors[1].reason == emb.REASON_NOT_CONFIGURED
    assert len(world.api.sent()) == 1


# --- the limits ---------------------------------------------------------------------------------------------


def test_every_request_waits_for_its_slot_of_eight_a_second(settings: Settings) -> None:
    world = _world(settings, workers=1)
    world.api.script("с повтором", http_error(429))
    waited: list[int] = []
    limiter = world.client.rate
    original = limiter.wait

    def counted() -> float:
        waited.append(1)
        return original()

    limiter.wait = counted  # type: ignore[method-assign]
    world.embed(texts(10) + ["с повтором"])

    assert limiter.per_second == emb.REQUESTS_PER_SECOND == 8
    assert len(waited) == len(world.api.sent()) == 12
    # The fake clock stands still: the ninth request waits a second for its slot.
    assert 1.0 in world.clocks.slept


def test_past_the_turns_time_the_rest_is_deferred(settings: Settings) -> None:
    world = _world(settings)
    world.embed(texts(1))

    result = world.embed(texts(4), until=world.clocks.mono - 1)

    assert [vector.status for vector in result.vectors] == [emb.CACHED] + [emb.DEFERRED] * 3
    assert {vector.reason for vector in result.vectors[1:]} == {emb.REASON_OUT_OF_TIME}
    assert len(world.api.sent()) == 1 and len(_rows(world.service)) == 1


def test_a_failing_provider_opens_the_breaker_and_the_rest_waits(settings: Settings) -> None:
    world = _world(settings, workers=1)
    batch = texts(6)
    for text in batch:
        world.api.script(text, *(http_error(503) for _ in range(3)))

    result = world.embed(batch)

    # Three failures of the first text, two of the second: five in a row, and no third try.
    assert len(world.api.sent()) == 5
    assert [vector.status for vector in result.vectors] == [emb.FAILED, emb.FAILED] + [emb.DEFERRED] * 4
    assert {vector.reason for vector in result.vectors[2:]} == {emb.REASON_BREAKER}
    assert world.client.breaker.state() == "open"


# --- the version of the model, the facets of a brief ------------------------------------------------------


def test_a_new_version_of_the_model_makes_the_kept_vectors_again(settings: Settings) -> None:
    world = _world(settings)
    world.embed(["старый текст"])
    world.api.version = "15.10.2026"
    world.rebuild()

    result = world.embed(["старый текст", "новый текст"])

    assert len(world.api.sent()) == 1 + 2, "the new text, then the kept one of the old version again"
    assert {vector.model_version for vector in result.vectors} == {"15.10.2026"}
    assert {row["model_version"] for row in _kept(world.service).values()} == {"15.10.2026"}
    # The process knows the version now: a vector of the old one is not handed out at all.
    world.service.discovery_store.put_vectors(  # type: ignore[union-attr]
        "yandexai", "text-embeddings-v2-doc", 256, [(text_digest("третий текст"), values_of("третий текст"), VERSION)], now=NOW
    )
    assert world.embed(["третий текст"]).vectors[0].model_version == "15.10.2026"


def test_the_facets_of_a_brief_stay_the_owners_and_never_reach_the_shared_file(settings: Settings) -> None:
    world = _world(settings)
    facets = ["ипотека в Казани", "ставки по вкладам"]

    first = world.embed(facets, kind=emb.KIND_QUERY)
    again = world.embed(facets, kind=emb.KIND_QUERY)
    other = add_moderator(world.service, "editor.other")
    modes.store_mode(world.service, other, modes.MODE_SHADOW, by="test")
    with discovery_billing(world.service, other, payer=world.admin, budget=False):
        theirs = world.client.embed_queries(facets, owner=other)

    calls = world.api.sent()
    assert [call.body["modelUri"] for call in calls] == [f"emb://{FOLDER}/text-embeddings-v2-query/latest"] * 4
    assert [vector.status for vector in first.vectors + again.vectors + theirs.vectors] == (
        [emb.EMBEDDED] * 2 + [emb.CACHED] * 2 + [emb.EMBEDDED] * 2
    )
    assert _kept(world.service) == {}


def test_the_plans_headlines_are_read_by_the_doc_model_and_stay_the_owners(settings: Settings) -> None:
    """Step DS-3.3: `hyde_texts` are the owner's words the `-doc` model reads -- the owner's memory, never the file."""

    world = _world(settings)
    headlines = ["В Казани сдали жилой комплекс на 300 квартир"]

    with world.billing(), usage_owner("discovery_run", RUN):
        first = world.client.embed_private_documents(headlines, owner=world.owner)
        again = world.client.embed_private_documents(headlines, owner=world.owner)
    other = add_moderator(world.service, "editor.other")
    modes.store_mode(world.service, other, modes.MODE_SHADOW, by="test")
    with discovery_billing(world.service, other, payer=world.admin, budget=False):
        theirs = world.client.embed_private_documents(headlines, owner=other)

    calls = world.api.sent()
    assert [call.body["modelUri"] for call in calls] == [f"emb://{FOLDER}/text-embeddings-v2-doc/latest"] * 2
    assert [vector.status for vector in first.vectors + again.vectors + theirs.vectors] == [emb.EMBEDDED, emb.CACHED, emb.EMBEDDED]
    assert _kept(world.service) == {}
    # The same text as a candidate's is the shared file's, and asked again: the owner's copy is no candidate's.
    candidate = world.embed(headlines)
    assert [vector.status for vector in candidate.vectors] == [emb.EMBEDDED] and _kept(world.service)


# --- GigaChat, the reserve ----------------------------------------------------------------------------------


def _gigachat_rate(service: AINewsService) -> None:
    rate = Rate("gigachat", "Embeddings", "input", "RUB", 14 * MICRO, "2026-10-01T00:00:00", "any", "test")
    with service.db.lock:
        service.db.insert_usage_rate(rate, source="manual", created_by="test")


def test_gigachat_is_off_until_it_has_a_price_then_v1s_token_and_one_request_for_several_texts(settings: Settings) -> None:
    world = _world(settings)
    choice = emb.store_choice(world.service.db, {"provider": "gigachat"}, by="test")
    assert choice == emb.EmbeddingChoice("gigachat", "Embeddings", "Embeddings", 1024)

    with pytest.raises(RuntimeError, match="do not price gigachat/Embeddings"):
        world.embed(texts(2))
    assert world.api.calls == []

    _gigachat_rate(world.service)
    result = world.embed(texts(3))
    world.embed(texts(5))

    [oauth] = world.api.sent("oauth")
    assert oauth.url == world.service.settings.gigachat_oauth_url
    assert oauth.headers["Authorization"] == f"Basic {GIGACHAT_KEY}" and oauth.headers["RqUID"]
    assert oauth.body == f"scope={world.service.settings.gigachat_scope}"
    first, second = world.api.sent("gigachat")
    assert first.url == "https://api.giga.chat/v1/embeddings"
    assert first.headers["Authorization"] == "Bearer giga-bearer-1"
    assert first.body == {"model": "Embeddings", "input": texts(3)}
    assert second.body["input"] == texts(5)[3:], "the kept vectors are not asked again"
    assert {vector.series for vector in result.vectors} == {("gigachat", "Embeddings", 1024, "")}
    rows = _rows(world.service)
    assert [(row["provider"], row["model"], row["raw"]["requests"]) for row in rows] == [("gigachat", "Embeddings", 1)] * 2
    assert rows[0]["cost_micros"] == round(rows[0]["input_tokens"] * 14)
    assert world.service.db.usage_unpriced_count("2026-10-01", "2026-10-31") == 0


def test_gigachat_is_never_used_for_a_restricted_topic(settings: Settings) -> None:
    world = _world(settings)
    emb.store_choice(world.service.db, {"provider": "gigachat"}, by="test")
    _gigachat_rate(world.service)

    with pytest.raises(emb.EmbeddingsRefused) as refused:
        world.embed(texts(2), restricted=True)

    assert refused.value.code == emb.CODE_RESTRICTED_TOPIC
    assert world.api.calls == []


def test_a_gigachat_embedding_is_priced_by_its_input_alone() -> None:
    assert units_for("gigachat", "Embeddings") == units_for("gigachat", "EmbeddingsGigaR") == ("input",)
    assert units_for("gigachat", "GigaChat-2-Max") == ("input", "input_cached", "output")
    with pytest.raises(ValueError, match="unit for gigachat Embeddings"):
        validate_rate_fields(
            provider="gigachat", model="Embeddings", unit="output", window="any", currency="RUB",
            price="14", effective_from="2026-10-01T00:00:00",
        )


# --- the platform's choice ------------------------------------------------------------------------------------


def test_the_choice_is_checked_and_another_provider_starts_from_its_own_defaults(settings: Settings, caplog) -> None:
    world = _world(settings)
    db = world.service.db
    assert emb.load_choice(db) == emb.DEFAULT_CHOICE
    for bad in ({"provider": "openai"}, {"dims": "0"}, {"doc_model": "emb://folder/x"}, {"colour": "red"}):
        with pytest.raises(ValueError):
            emb.store_choice(db, bad, by="test")
    assert emb.load_choice(db) == emb.DEFAULT_CHOICE

    assert emb.store_choice(db, {"dims": "512"}, by="test").dims == 512
    gigachat = emb.store_choice(db, {"provider": "gigachat", "doc_model": "EmbeddingsGigaR"}, by="test")
    assert gigachat == emb.EmbeddingChoice("gigachat", "EmbeddingsGigaR", "Embeddings", 1024)
    assert emb.store_choice(db, {"provider": "yandexai"}, by="test") == emb.DEFAULT_CHOICE

    db.write_runtime_setting(emb.EMBEDDING_SETTING_KEY, '["not", "an", "object"]')
    assert emb.load_choice(db) == emb.DEFAULT_CHOICE
    assert "the default is in force" in caplog.text


def test_the_operators_command_shows_and_sets_the_model(tmp_path: Path, capsys) -> None:
    path = tmp_path / "service.sqlite3"
    Database(str(path)).init_schema()

    assert emb.main(["--database", str(path), "set", "doc_model=text-search-doc", "query_model=text-search-query"]) == 0
    assert "doc_model: text-search-doc" in capsys.readouterr().out
    assert emb.main(["--database", str(path), "show"]) == 0
    assert "query_model: text-search-query" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="dims"):
        emb.main(["--database", str(path), "set", "dims=many"])
    with pytest.raises(SystemExit, match="database not found"):
        emb.main(["--database", str(tmp_path / "absent.sqlite3"), "show"])
